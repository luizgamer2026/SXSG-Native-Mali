/* Standalone Vulkan execution of production barriers. No game assets required. */
#include <vulkan/vulkan_core.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define OK(x) do { VkResult r_=(x); if (r_ != VK_SUCCESS) { fprintf(stderr, #x " returned %d\n", r_); return 1; } } while (0)
/* PRODUCTION_BARRIERS */
/* SPIRV */
int main(void) {
    VkApplicationInfo ai={.sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,.apiVersion=VK_API_VERSION_1_1};
    VkInstanceCreateInfo ii={.sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,.pApplicationInfo=&ai};
    VkInstance in; OK(vkCreateInstance(&ii,NULL,&in));
    uint32_t nd=0; OK(vkEnumeratePhysicalDevices(in,&nd,NULL)); if (!nd) return 77;
    VkPhysicalDevice *devices=calloc(nd,sizeof *devices); OK(vkEnumeratePhysicalDevices(in,&nd,devices));
    VkPhysicalDevice pd=devices[0]; free(devices);
    uint32_t nq=0; vkGetPhysicalDeviceQueueFamilyProperties(pd,&nq,NULL);
    VkQueueFamilyProperties *qp=calloc(nq,sizeof *qp); vkGetPhysicalDeviceQueueFamilyProperties(pd,&nq,qp);
    uint32_t family=0; while(family<nq && !(qp[family].queueFlags & VK_QUEUE_COMPUTE_BIT)) family++;
    free(qp); if(family==nq) return 77;
    float prio=1; VkDeviceQueueCreateInfo qi={.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,.queueFamilyIndex=family,.queueCount=1,.pQueuePriorities=&prio};
    VkDeviceCreateInfo di={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.queueCreateInfoCount=1,.pQueueCreateInfos=&qi};
    VkDevice dev; OK(vkCreateDevice(pd,&di,NULL,&dev)); VkQueue queue; vkGetDeviceQueue(dev,family,0,&queue);
    VkBufferCreateInfo bi={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=64,.usage=VK_BUFFER_USAGE_STORAGE_BUFFER_BIT|VK_BUFFER_USAGE_TRANSFER_SRC_BIT|VK_BUFFER_USAGE_TRANSFER_DST_BIT|VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT,.sharingMode=VK_SHARING_MODE_EXCLUSIVE};
    VkBuffer buf; OK(vkCreateBuffer(dev,&bi,NULL,&buf)); VkMemoryRequirements mr; vkGetBufferMemoryRequirements(dev,buf,&mr);
    VkPhysicalDeviceMemoryProperties mp; vkGetPhysicalDeviceMemoryProperties(pd,&mp); uint32_t mt=0;
    while(mt<mp.memoryTypeCount && (!(mr.memoryTypeBits&(1u<<mt)) || (mp.memoryTypes[mt].propertyFlags & (VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT)) != (VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT))) mt++;
    if(mt==mp.memoryTypeCount) return 77;
    VkMemoryAllocateInfo ma={.sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,.allocationSize=mr.size,.memoryTypeIndex=mt}; VkDeviceMemory mem; OK(vkAllocateMemory(dev,&ma,NULL,&mem)); OK(vkBindBufferMemory(dev,buf,mem,0));
    VkDescriptorSetLayoutBinding binding={.binding=0,.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,.descriptorCount=1,.stageFlags=VK_SHADER_STAGE_COMPUTE_BIT};
    VkDescriptorSetLayoutCreateInfo li={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,.bindingCount=1,.pBindings=&binding}; VkDescriptorSetLayout layout; OK(vkCreateDescriptorSetLayout(dev,&li,NULL,&layout));
    VkPushConstantRange pc={.stageFlags=VK_SHADER_STAGE_COMPUTE_BIT,.size=12}; VkPipelineLayoutCreateInfo pi={.sType=VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,.setLayoutCount=1,.pSetLayouts=&layout,.pushConstantRangeCount=1,.pPushConstantRanges=&pc}; VkPipelineLayout pl; OK(vkCreatePipelineLayout(dev,&pi,NULL,&pl));
    VkShaderModuleCreateInfo si={.sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,.codeSize=sizeof shader_spv,.pCode=shader_spv}; VkShaderModule sm; OK(vkCreateShaderModule(dev,&si,NULL,&sm));
    VkComputePipelineCreateInfo ci={.sType=VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,.stage={.sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,.stage=VK_SHADER_STAGE_COMPUTE_BIT,.module=sm,.pName="main"},.layout=pl}; VkPipeline pipe; OK(vkCreateComputePipelines(dev,VK_NULL_HANDLE,1,&ci,NULL,&pipe));
    VkDescriptorPoolSize ps={.type=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,.descriptorCount=1}; VkDescriptorPoolCreateInfo pci={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,.maxSets=1,.poolSizeCount=1,.pPoolSizes=&ps}; VkDescriptorPool pool; OK(vkCreateDescriptorPool(dev,&pci,NULL,&pool));
    VkDescriptorSetAllocateInfo da={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,.descriptorPool=pool,.descriptorSetCount=1,.pSetLayouts=&layout}; VkDescriptorSet ds; OK(vkAllocateDescriptorSets(dev,&da,&ds));
    VkDescriptorBufferInfo db={.buffer=buf,.range=64}; VkWriteDescriptorSet dw={.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,.dstSet=ds,.dstBinding=0,.descriptorCount=1,.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,.pBufferInfo=&db}; vkUpdateDescriptorSets(dev,1,&dw,0,NULL);
    VkCommandPoolCreateInfo cpi={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=family}; VkCommandPool cp; OK(vkCreateCommandPool(dev,&cpi,NULL,&cp));
    VkCommandBufferAllocateInfo ca={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=cp,.level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1}; VkCommandBuffer cb; OK(vkAllocateCommandBuffers(dev,&ca,&cb));
    VkCommandBufferBeginInfo begin={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO}; OK(vkBeginCommandBuffer(cb,&begin));
    vkCmdFillBuffer(cb,buf,0,16,7); vkCmdFillBuffer(cb,buf,16,12,1);
    vk_barrier_transfer_after(cb); vk_barrier_compute_before(cb,1);
    // As in the replay, snapshot GPU-produced group counts before dispatch.
    VkBufferCopy args={.srcOffset=16,.dstOffset=28,.size=12}; vkCmdCopyBuffer(cb,buf,buf,1,&args);
    VkMemoryBarrier ib={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.dstAccessMask=VK_ACCESS_INDIRECT_COMMAND_READ_BIT};
    vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_DRAW_INDIRECT_BIT,0,1,&ib,0,NULL,0,NULL);
    vkCmdBindPipeline(cb,VK_PIPELINE_BIND_POINT_COMPUTE,pipe); vkCmdBindDescriptorSets(cb,VK_PIPELINE_BIND_POINT_COMPUTE,pl,0,1,&ds,0,NULL);
    uint32_t p1[3]={0,1,2}; vkCmdPushConstants(cb,pl,VK_SHADER_STAGE_COMPUTE_BIT,0,sizeof p1,p1); vkCmdDispatchIndirect(cb,buf,28); vk_barrier_compute_after(cb);
    vk_barrier_compute_before(cb,0); uint32_t p2[3]={1,2,3}; vkCmdPushConstants(cb,pl,VK_SHADER_STAGE_COMPUTE_BIT,0,sizeof p2,p2); vkCmdDispatch(cb,1,1,1); vk_barrier_compute_after(cb);
    // An unrelated transfer between compute producers and consumers must not
    // lose visibility of the earlier compute write to word 2.
    vk_barrier_transfer_before(cb); vkCmdFillBuffer(cb,buf,0,4,11); vk_barrier_transfer_after(cb);
    vk_barrier_compute_before(cb,0); uint32_t p3[3]={2,1,2}; vkCmdPushConstants(cb,pl,VK_SHADER_STAGE_COMPUTE_BIT,0,sizeof p3,p3); vkCmdDispatch(cb,1,1,1); vk_barrier_compute_after(cb);
    vk_barrier_transfer_before(cb); VkBufferCopy copy={.srcOffset=4,.dstOffset=12,.size=4}; vkCmdCopyBuffer(cb,buf,buf,1,&copy);
    VkMemoryBarrier hb={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.dstAccessMask=VK_ACCESS_HOST_READ_BIT}; vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&hb,0,NULL,0,NULL);
    OK(vkEndCommandBuffer(cb)); VkSubmitInfo sub={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cb}; OK(vkQueueSubmit(queue,1,&sub,VK_NULL_HANDLE)); OK(vkQueueWaitIdle(queue));
    uint32_t *mapped; OK(vkMapMemory(dev,mem,0,16,0,(void **)&mapped)); if(mapped[0]!=11 || mapped[1]!=93 || mapped[2]!=46 || mapped[3]!=93) { fprintf(stderr,"unexpected words %u %u %u %u\n",mapped[0],mapped[1],mapped[2],mapped[3]); return 1; } vkUnmapMemory(dev,mem);
    vkDestroyCommandPool(dev,cp,NULL); vkDestroyDescriptorPool(dev,pool,NULL); vkDestroyPipeline(dev,pipe,NULL); vkDestroyShaderModule(dev,sm,NULL); vkDestroyPipelineLayout(dev,pl,NULL); vkDestroyDescriptorSetLayout(dev,layout,NULL); vkDestroyBuffer(dev,buf,NULL); vkFreeMemory(dev,mem,NULL); vkDestroyDevice(dev,NULL); vkDestroyInstance(in,NULL); puts("transfer/compute dependency chain passed"); return 0;
}
